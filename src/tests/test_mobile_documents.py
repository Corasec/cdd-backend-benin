"""CouchDB documents read by the mobile app 1.0.0, still used in the field.

The app has no other source of data: a missing field, another type or a wrong link hides
the work of an agent. Expected fields: the ones found in the production databases.
"""

import json
from unittest import mock

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard.utils import sync_tasks
from process_manager.models import Task
from tests.base import ProjectTestCase

NULL = type(None)
COMMON = {"_id": str, "_rev": str, "type": str, "name": str, "description": str}
LEVEL = {"administrative_level_id": str, "project_id": str, "order": int, "sql_id": int}
DOCUMENTS = {
    "project": {**COMMON, "sql_id": int},
    "phase": {**COMMON, **LEVEL, "capacity_attachments": list},
    "activity": {
        **COMMON,
        **LEVEL,
        "phase_id": str,
        "total_tasks": int,
        "completed_tasks": int,
        "capacity_attachments": list,
    },
    "task": {
        **COMMON,
        **LEVEL,
        "administrative_level_name": str,
        "phase_id": str,
        "phase_name": str,
        "activity_id": str,
        "activity_name": str,
        "manager_role": str,
        "completed": bool,
        "completed_date": (str, NULL),
        "last_updated": (str, NULL),
        "capacity_attachments": list,
        "support_attachments": bool,
        "attachments": list,
        "form": list,
        "form_response": list,
    },
}


class MobileDocumentsTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        output = mock.patch("builtins.print")
        output.start()
        self.addCleanup(output.stop)
        self.create_process()
        Task.objects.update(manager_role=AGENT_ROLE.FC)

    def find(self, **selector):
        """LocalDatabase.find of the app."""
        return self.couch[self.db_name].get_query_result(selector)[:]

    def create_agent(self, role=AGENT_ROLE.FC, level=ADMINISTRATIVE_LEVEL_TYPE.VILLAGE):
        agent = self.create_facilitator()
        Facilitator.objects.update(role=role)
        self.db_name = agent.no_sql_db_name
        villages = [{"id": "12", "name": "V1"}, {"id": "13", "name": "V2"}]
        self.find(type="facilitator")[0]["administrative_levels"] = villages
        for village in villages:
            self.couch["administrative_levels"].create_document(
                {
                    "type": "administrative_level",
                    "administrative_id": village["id"],
                    "administrative_level": level,
                    "name": village["name"],
                }
            )
        return agent

    def test_documents_have_the_expected_fields(self):
        self.create_agent()
        sync_tasks()
        for doc_type, fields in DOCUMENTS.items():
            docs = self.find(type=doc_type)
            self.assertTrue(docs, doc_type)
            for doc in docs:
                self.assertEqual(set(fields) - set(doc), set(), doc_type)
                for field, expected in fields.items():
                    with self.subTest(f"{doc_type}.{field}"):
                        self.assertIsInstance(doc[field], expected)
                json.dumps(doc)  # CouchDB only stores JSON

    def test_app_finds_its_tasks_from_screen_to_screen(self):
        self.create_agent()
        sync_tasks()
        # SelectVillage, VillageDetail, PhaseDetail then ActivityDetail
        villages = self.find(type="facilitator")[0]["administrative_levels"]
        for village in villages:
            phases = self.find(type="phase", administrative_level_id=village["id"])
            self.assertEqual([p["name"] for p in phases], ["Ph1"])
            activities = self.find(type="activity", phase_id=phases[0]["_id"])
            self.assertEqual([a["name"] for a in activities], ["A1"])
            tasks = self.find(type="task", activity_id=activities[0]["_id"])
            self.assertEqual([t["name"] for t in tasks], ["T1", "T2"])
            for task in tasks:
                self.assertEqual(task["administrative_level_name"], village["name"])
                self.assertIs(task["completed"], False)
        self.assertEqual(len(self.find(type="task")), 4)

    def test_form_of_a_task_is_sent_unchanged(self):
        form = [{"page": {"type": "object", "properties": {"n": {"type": "number"}}}}]
        Task.objects.filter(pk=self.tasks[0].pk).update(form=form)
        self.create_agent()
        sync_tasks()
        sync_tasks()  # the form is only copied to existing tasks
        task = self.find(type="task", sql_id=self.tasks[0].pk)[0]
        self.assertEqual(task["form"], form)

    def test_agent_sheet_after_an_update_on_the_dashboard(self):
        self.create_agent()
        doc = self.find(type="facilitator")[0]
        doc.update(name="AWA", email="a@b.bj", phone="1", sex="Mme", role="FC")
        levels = self.couch["administrative_levels"]
        self.login(admin=True)
        agent = Facilitator.objects.get()
        village = [{"id": "13", "name": "V2"}]
        form = {"name": "", "email": "", "phone": "2", "sex": "Mme"}
        with mock.patch(
            "dashboard.facilitators.forms.get_administrative_levels_by_level",
            return_value=list(levels.values()),
        ), mock.patch(
            "dashboard.facilitators.forms.get_administrative_level_choices",
            return_value=[("", "")],
        ):
            response = self.client.post(
                f"/fr/facilitators/{agent.pk}/update/",
                {**form, "administrative_levels": json.dumps(village)},
            )
        self.assertEqual(response.status_code, 302)
        doc = self.find(type="facilitator")[0]
        # the home screen of the app searches forever for an agent without a name
        self.assertEqual(doc["name"], "AWA")
        self.assertEqual((doc["email"], doc["phone"], doc["role"]), ("", "2", "FC"))
        self.assertEqual(doc["administrative_levels"], village)

    def test_agent_page_opens_for_every_role(self):
        self.login()
        roles = {
            AGENT_ROLE.FC: ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
            AGENT_ROLE.SC: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
            AGENT_ROLE.FT: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
            AGENT_ROLE.FGB: ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
            AGENT_ROLE.ACSDCC: ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT,
        }
        self.create_agent()
        for role, level in roles.items():
            Facilitator.objects.update(role=role)
            for doc in self.couch["administrative_levels"].values():
                doc["administrative_level"] = level
            with self.subTest(role):
                response = self.client.get(f"/fr/facilitators/{self.db_name}/")
                self.assertEqual(response.status_code, 200)
