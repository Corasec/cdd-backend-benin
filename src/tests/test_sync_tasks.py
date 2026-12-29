import copy
from unittest import mock

from django.test import SimpleTestCase

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard.utils import sync_tasks
from process_manager.attachments import merge_attachments
from process_manager.models import Task
from tests.base import ProjectTestCase


def item(name, order, uri=None, **kwargs):
    file = {"uri": uri, "width": 10} if uri else None
    return {"name": name, "order": order, "type": "t", "attachment": file, **kwargs}


def summary(attachments):
    return [
        (a["name"], a["order"], (a["attachment"] or {}).get("uri")) for a in attachments
    ]


class MergeAttachmentsTest(SimpleTestCase):
    def test_files_follow_their_name_when_the_model_order_changes(self):
        merged = merge_attachments(
            [item("B", 0), item("A", 1)], [item("A", 0, "a.jpg"), item("B", 1, "b.jpg")]
        )
        self.assertEqual(summary(merged), [("B", 0, "b.jpg"), ("A", 1, "a.jpg")])

    def test_new_attachment_of_the_model_is_added_empty(self):
        merged = merge_attachments(
            [item("N", 0), item("A", 1)], [item("A", 0, "a.jpg")]
        )
        self.assertEqual(summary(merged), [("N", 0, None), ("A", 1, "a.jpg")])

    def test_attachment_removed_from_the_model_is_kept_only_with_a_file(self):
        merged = merge_attachments(
            [item("A", 0)], [item("X", 0, "x.jpg"), item("Y", 1), item("A", 2)]
        )
        self.assertEqual(summary(merged), [("A", 0, None), ("X", 1, "x.jpg")])

    def test_duplicate_created_by_the_mobile_app(self):
        # model numbered 0, 1, 3: the app wrote the file at index 3
        model = [item("A", 0), item("B", 1), item("C", 3)]
        agent = [item("A", 0, "a.jpg"), item("B", 1), item("C", 3), item("C", 3, "c.jpg")]
        self.assertEqual(
            summary(merge_attachments(model, agent)),
            [("A", 0, "a.jpg"), ("B", 1, None), ("C", 2, "c.jpg")],
        )

    def test_two_different_files_with_the_same_name_are_kept(self):
        merged = merge_attachments(
            [item("A", 0)], [item("A", 0, "1.jpg"), item("A", 1, "2.jpg")]
        )
        self.assertEqual(summary(merged), [("A", 0, "1.jpg"), ("A", 1, "2.jpg")])

    def test_file_not_sent_yet_is_kept(self):
        merged = merge_attachments([], [item("A", 0, "file:///data/a.jpg")])
        self.assertEqual(summary(merged), [("A", 0, "file:///data/a.jpg")])

    def test_merge_is_stable_and_does_not_change_its_arguments(self):
        model = [item("A", 0), item("C", 3)]
        agent = [item("C", 3), item("C", 3, "c.jpg", extra=1), item("X", 7, "x.jpg")]
        before = copy.deepcopy((model, agent))
        once = merge_attachments(model, agent)
        self.assertEqual((model, agent), before)
        self.assertEqual(merge_attachments(model, once), once)
        self.assertEqual(once[1]["extra"], 1)

    def test_missing_lists(self):
        self.assertEqual(merge_attachments(None, None), [])


class SyncTasksTest(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        Task.objects.update(manager_role=AGENT_ROLE.FC)
        self.agent = self.create_facilitator()
        Facilitator.objects.update(role=AGENT_ROLE.FC)
        self.db = self.couch[self.agent.no_sql_db_name]
        next(iter(self.db.values()))["administrative_levels"] = [
            {"id": "12", "name": "VILLAGE"}
        ]
        self.couch["administrative_levels"].create_document(
            {
                "administrative_id": "12",
                "administrative_level": ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
            }
        )
        self.model = self.couch["process_design"][
            Task.objects.get(pk=self.tasks[0].pk).couch_id
        ]
        self.model["attachments"] = [item("A", 0), item("B", 1), item("C", 3)]

        self.writes = []
        test = self

        class Document(dict):
            def __init__(self, database, doc_id):
                super().__init__(_id=doc_id)
                self.database = database

            @staticmethod
            def field_set(doc, key, value):
                doc[key] = value

            def save(self):
                test.writes.append(self["_id"])
                self.database[self["_id"]].update(copy.deepcopy(dict(self)))

        for target in (
            mock.patch("cloudant.document.Document", Document),
            mock.patch("builtins.print"),
        ):
            target.start()
            self.addCleanup(target.stop)

    def agent_task(self):
        return next(
            d
            for d in self.db.values()
            if d["type"] == "task" and d["sql_id"] == self.tasks[0].pk
        )

    def test_new_tasks_are_numbered_like_the_list(self):
        sync_tasks()
        self.assertEqual([a["order"] for a in self.agent_task()["attachments"]], [0, 1, 2])

    def test_second_run_writes_nothing(self):
        sync_tasks()
        sync_tasks()
        self.writes.clear()
        sync_tasks()
        self.assertEqual(self.writes, [])

    def test_work_of_the_agent_is_kept(self):
        sync_tasks()
        response = [{"profilVillageRenseigne": "Oui", "habitants": 0}]
        self.agent_task().update(
            completed=True,
            form_response=response,
            attachments=[item("A", 0, "a.jpg"), item("B", 1, "b.jpg"), item("C", 2)],
        )
        self.model["attachments"] = [item("B", 0), item("C", 1)]
        Task.objects.filter(pk=self.tasks[0].pk).update(name="Nouveau nom")
        sync_tasks()
        task = self.agent_task()
        self.assertEqual(task["name"], "Nouveau nom")
        self.assertTrue(task["completed"])
        self.assertEqual(task["form_response"], response)
        self.assertEqual(
            summary(task["attachments"]),
            [("B", 0, "b.jpg"), ("C", 1, None), ("A", 2, "a.jpg")],
        )
