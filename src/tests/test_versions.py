"""The choice between the version of the site and a hidden one."""

from django.urls import reverse

from dashboard.models import Change
from fieldwork.couchdb import AgentCopy, copy_levels
from fieldwork.models import AgentFile, AgentRecord, AgentTask, OtherVersion
from tests.test_fieldwork import SENT, CopyTestCase

PHONE = "file:///data/a.jpg"
AJAX = {"X-Requested-With": "XMLHttpRequest"}


class VersionsTests(CopyTestCase):
    def setUp(self):
        super().setUp()
        self.login(admin=True)
        copy_levels(write=True)
        self.doc = next(
            d for d in self.db.values() if d["type"] == "task" and not d["completed"]
        )
        self.doc.update(
            attachments=[{"name": "PV", "attachment": {"uri": PHONE}}],
            form_response=[{"membres": [{"nom": "BIO"}]}],
            form=[
                {"options": {"fields": {"membres": {"label": "Membres du comité"}}}},
            ],
        )
        self.add_conflict(
            self.doc,
            attachments=[{"name": "PV", "attachment": {"uri": f"{SENT}a.jpg"}}],
            form_response=[{"membres": [{"nom": "ALI", "tel": "01"}], "total": 3}],
            completed=True,
            completed_date="2025-10-1 9:0:0",
        )
        self.copy()

    @property
    def task(self):
        return AgentTask.objects.get(couch_id=self.doc["_id"])

    @property
    def url(self):
        return reverse("dashboard:checks:versions", args=[self.task.pk])

    def choose(self, *fields, **data):
        version = OtherVersion.objects.first().pk
        data = {"rev": self.task.couch_rev, **dict.fromkeys(fields, version), **data}
        return self.client.post(self.url, data, follow=True)

    def hidden(self):
        url = reverse("dashboard:checks:results")
        page = self.client.get(url, {"list": "hidden"}, headers=AJAX)
        return page.context["rows"]

    def test_only_what_loses_nothing_is_already_selected(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Membres du comité")
        selected = {q.field: q.options[0].selected for q in page.context["questions"]}
        self.assertEqual(
            selected,
            {
                "answer:0/membres": False,
                "answer:0/total": True,
                "file:PV": True,
                "completed:": False,
            },
        )

    def test_choice(self):
        (row,) = self.hidden()
        self.assertEqual((row.files, row.completed), (["PV"], True))
        before = repr(sorted(self.doc.items()))
        self.choose("answer:0/total", "file:PV", "completed:")
        task = self.task
        # the lines of two people are never joined
        self.assertEqual(task.answers, [{"membres": [{"nom": "BIO"}], "total": 3}])
        self.assertTrue(task.completed)
        file = task.files.get()
        self.assertEqual(
            (file.status, file.path), (AgentFile.RECEIVED, "proof_of_work/a.jpg")
        )
        self.assertEqual(self.hidden(), [])
        self.assertEqual(AgentCopy(self.fc).changes, 0)
        self.assertEqual(repr(sorted(self.doc.items())), before)
        self.assertEqual(self.db.writes, [])
        self.assertIn("total", str(Change.objects.first().values).lower())

    def test_whole_answer_is_taken(self):
        self.choose("answer:0/membres")
        self.assertEqual(
            self.task.answers, [{"membres": [{"nom": "ALI", "tel": "01"}]}]
        )

    def test_choice_stays_after_a_new_copy_but_the_phone_has_the_last_word(self):
        self.choose("answer:0/membres", "answer:0/total", "file:PV", "completed:")
        newer = {"name": "PV", "attachment": {"uri": f"{SENT}new.jpg"}}
        self.edit(
            self.doc,
            attachments=[newer],
            form_response=[{"membres": [{"nom": "CHABI"}]}],
            last_updated="2025-12-1 8:0:0",
        )
        self.copy()
        task = self.task
        self.assertEqual(task.answers, [{"membres": [{"nom": "CHABI"}], "total": 3}])
        self.assertEqual(task.files.get().path, "proof_of_work/new.jpg")
        self.assertFalse(task.completed)

    def test_keep_the_site_then_change_of_mind(self):
        self.choose()
        self.assertEqual(self.task.answers, self.doc["form_response"])
        self.assertEqual(self.hidden(), [])
        url = reverse("dashboard:checks:versions_cancel", args=[self.task.pk])
        self.client.post(url)
        self.assertEqual(len(self.hidden()), 1)
        self.choose("answer:0/total")
        self.client.post(url)
        self.assertEqual(self.task.answers, self.doc["form_response"])

    def test_refused_choices(self):
        self.assertContains(
            self.choose("answer:0/total", rev="old"), "La tâche a changé"
        )
        self.choose(**{"answer:0/total": "999"})
        self.assertEqual(self.task.choices, [])
        AgentRecord.objects.update(source=AgentRecord.APP)
        OtherVersion.objects.update(status=OtherVersion.TO_REVIEW)
        self.assertContains(self.choose("answer:0/total"), "nouvelle application")
        self.assertEqual(self.task.choices, [])

    def test_only_an_administrator_chooses(self):
        self.login()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.choose().status_code, 404)
        (row,) = self.hidden()
        self.assertEqual(row.answers, 2)
