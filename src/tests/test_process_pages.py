from django.contrib.messages import get_messages
from django.urls import reverse

from process_manager.models import Activity, Phase, Project, Task
from tests.base import ProjectTestCase


class ProcessPagesTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        self.login(admin=True)
        self.design = self.couch["process_design"]

    def post(self, name, /, *args, **data):
        return self.client.post(reverse(f"dashboard:{name}", args=args), data)

    def test_create_each_element(self):
        activity = self.activities[1]
        cases = [
            ("projects:create", [], Project, "projects:list", []),
            ("phases:create", [], Phase, "phases:list", []),
            (
                "activities:create_activity",
                [self.phase.pk],
                Activity,
                "phases:phase_Detail",
                [self.phase.pk],
            ),
            (
                "tasks:create_task",
                [activity.pk],
                Task,
                "activities:activity_Detail",
                [activity.pk],
            ),
        ]
        for name, args, model, target, target_args in cases:
            with self.subTest(name=name):
                response = self.post(
                    name, *args, name="Nouveau", description="d", manager_role="SC"
                )
                # a redirection: refreshing the page does not create it again
                self.assertRedirects(
                    response, reverse(f"dashboard:{target}", args=target_args)
                )
                obj = model.objects.get(name="Nouveau")
                doc = self.design[obj.couch_id]
                self.assertEqual((doc["name"], doc["sql_id"]), ("Nouveau", obj.pk))
        task = Task.objects.get(name="Nouveau")
        self.assertEqual((task.phase, task.project), (self.phase, self.project))
        self.assertEqual(task.manager_role, "SC")
        activity.refresh_from_db()
        self.assertEqual(activity.total_tasks, 1)
        self.assertEqual(self.design[activity.couch_id]["total_tasks"], 1)

    def test_new_element_is_last(self):
        self.post("tasks:delete", self.tasks[0].pk)
        self.post(
            "tasks:create_task",
            self.activities[0].pk,
            name="T3",
            description="d",
            manager_role="FC",
        )
        orders = Task.objects.order_by("order").values_list("name", "order")
        self.assertEqual(list(orders), [("T2", 2), ("T3", 3)])

    def test_name_already_used(self):
        url = reverse("dashboard:tasks:update", args=[self.tasks[0].pk])
        data = {"name": "T2", "description": "x", "manager_role": "FC"}
        self.assertContains(self.client.post(url, data), "déjà utilisé")
        # the error is shown and nothing is saved
        self.assertEqual(Task.objects.get(pk=self.tasks[0].pk).description, "d")

    def test_update_keeps_the_rest_of_the_document(self):
        task = self.tasks[0]
        self.design[task.couch_id]["capacity_attachments"] = ["guide.pdf"]
        response = self.post(
            "tasks:update", task.pk, name="T1", description="neuf", manager_role="SC"
        )
        self.assertRedirects(
            response,
            reverse("dashboard:activities:activity_Detail", args=[task.activity_id]),
        )
        doc = self.design[task.couch_id]
        self.assertEqual((doc["description"], doc["manager_role"]), ("neuf", "SC"))
        self.assertEqual(doc["capacity_attachments"], ["guide.pdf"])
        self.assertEqual(doc["order"], 1)

    def test_update_page_shows_its_own_element(self):
        url = reverse("dashboard:activities:update", args=[self.activities[1].pk])
        self.assertContains(self.client.get(url), 'value="A2"')

    def test_delete_a_task_updates_the_total(self):
        activity = self.activities[0]
        self.post("tasks:delete", self.tasks[0].pk)
        self.assertNotIn(self.tasks[0].couch_id, self.design)
        activity.refresh_from_db()
        self.assertEqual(activity.total_tasks, 1)
        self.assertEqual(self.design[activity.couch_id]["total_tasks"], 1)

    def test_delete_page_announces_the_contents(self):
        url = reverse("dashboard:phases:delete", args=[self.phase.pk])
        response = self.client.get(url)
        self.assertContains(response, "2 étape(s)")
        self.assertContains(response, "2 tâche(s)")
        self.assertEqual(Phase.objects.count(), 2)

    def test_delete_leaves_nothing_in_couchdb(self):
        self.post("phases:delete", self.phase.pk)
        left = {doc["name"] for doc in self.design.values()}
        self.assertEqual(left, {"COSO", "Ph2"})
        self.post("projects:delete", self.project.pk)
        self.assertEqual(len(self.design), 0)
        self.assertEqual(Phase.objects.count(), 0)

    def test_document_already_missing(self):
        del self.design[self.tasks[0].couch_id]
        response = self.post("tasks:delete", self.tasks[0].pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(list(get_messages(response.wsgi_request)), [])

    def test_unknown_element(self):
        for name in ("tasks:update", "tasks:delete", "tasks:task_detail"):
            url = reverse(f"dashboard:{name}", args=[9999])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_lists_and_details(self):
        activity, task = self.activities[0], self.tasks[0]
        pages = [
            ("projects:list", [], "COSO"),
            ("phases:list", [], "Ph2"),
            ("activities:list", [], "A2"),
            ("tasks:list", [], "Nom de la tâche"),
            ("phases:phase_Detail", [self.phase.pk], "A2"),
            ("activities:activity_Detail", [activity.pk], "T2"),
            ("tasks:task_detail", [task.pk], "T1"),
        ]
        for admin in (True, False):
            if not admin:
                self.login()
            for name, args, text in pages:
                with self.subTest(name=name, admin=admin):
                    page = self.client.get(reverse(f"dashboard:{name}", args=args))
                    self.assertContains(page, text)
                    deletes = "/delete/" in page.content.decode()
                    self.assertEqual(deletes, admin and name != "tasks:list")

    def test_task_shows_its_form_and_files(self):
        doc = self.design[self.tasks[0].couch_id]
        member = {"type": "object", "properties": {"genre": {"enum": ["F", "M"]}}}
        schema = {
            "required": ["membres"],
            "properties": {
                "membres": {"type": "array", "items": member},
                "jour": {"type": "string", "format": "date"},
            },
        }
        doc["form"] = [{"page": schema, "options": {"fields": {}}}]
        doc["attachments"] = [{"name": "Photo de la séance"}]
        url = reverse("dashboard:tasks:task_detail", args=[self.tasks[0].pk])
        response = self.client.get(url)
        self.assertEqual(
            [
                (f["label"], f["type"], f["required"], f["depth"])
                for f in response.context["fields"]
            ],
            [
                ("membres", "Liste à remplir", True, 0),
                ("genre", "Choix : F, M", False, 1),
                ("jour", "Date", False, 0),
            ],
        )
        self.assertContains(response, "Photo de la séance")
        self.client.copy = None
        self.tasks[0].versions.all().delete()
        self.assertContains(self.client.get(url), "pas encore copiés")

    def test_filters_of_the_tasks(self):
        def names(**params):
            response = self.client.get(
                reverse("dashboard:tasks:results"),
                params,
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            return [task.name for task in response.context["tasks"]]

        self.assertEqual(names(), ["T1", "T2"])
        self.assertEqual(names(q="t2"), ["T2"])
        self.assertEqual(names(activity=self.activities[1].pk), [])
