import re

from django.contrib.staticfiles import finders
from django.test import Client
from django.urls import get_resolver, reverse
from django.urls.resolvers import URLResolver

from authentication.models import Facilitator
from dashboard.maintenance import runs
from dashboard.maintenance.commands import COMMANDS
from fieldwork.models import AgentTask, FormVersion
from process_manager.models import Activity, FormField, Phase, Project, Task
from tests.base import ProjectTestCase

PUBLIC = {"login", "logout"}
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def dashboard_routes(resolver=None, namespaces=()):
    """Every (name, kwargs) of the dashboard, so that new pages are checked too."""
    for pattern in (resolver or get_resolver()).url_patterns:
        if isinstance(pattern, URLResolver):
            names = namespaces + ((pattern.namespace,) if pattern.namespace else ())
            yield from dashboard_routes(pattern, names)
        elif namespaces[:1] == ("dashboard",):
            kwargs = {
                name: 1 if type(converter).__name__ == "IntConverter" else "x"
                for name, converter in pattern.pattern.converters.items()
            }
            yield ":".join(namespaces + (pattern.name,)), kwargs


class AnonymousAccessTests(ProjectTestCase):
    def test_every_page_requires_a_login(self):
        self.create_process()
        routes = [r for r in dashboard_routes() if r[0].split(":")[-1] not in PUBLIC]
        self.assertGreater(len(routes), 35)
        for name, kwargs in routes:
            for method in ("get", "post"):
                with self.subTest(name=name, method=method):
                    url = reverse(name, kwargs=kwargs)
                    response = getattr(self.client, method)(url, **AJAX)
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response["Location"].startswith("/?next="))
        self.assertEqual(Project.objects.count(), 1)
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(FormField.objects.count(), 1)


class RestrictedActionsTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        self.deletions = [
            ("dashboard:tasks:delete", self.tasks[0]),
            ("dashboard:activities:delete", self.activities[0]),
            ("dashboard:phases:delete", self.phase),
            ("dashboard:projects:delete", self.project),
        ]
        self.moves = [
            ("dashboard:phases:MoveDown", self.phase, Phase),
            ("dashboard:activities:MoveDown", self.activities[0], Activity),
            ("dashboard:tasks:MoveDown", self.tasks[0], Task),
        ]

    def test_non_admin_cannot_change_anything(self):
        self.login()
        targets = [(name, obj) for name, obj, *_ in self.deletions + self.moves]
        for name, obj in targets:
            with self.subTest(name=name):
                url = reverse(name, args=[obj.pk])
                self.assertEqual(self.client.post(url).status_code, 404)
                obj.refresh_from_db()
        self.assertEqual(self.phase.order, 1)

    def test_every_writing_page_is_for_administrators(self):
        self.create_facilitator()
        self.login()
        words = re.compile(
            "create|update|delete|import|move|start|run|step|execute", re.I
        )
        routes = [r for r in dashboard_routes() if words.search(r[0].split(":")[-1])]
        self.assertGreater(len(routes), 20)
        for name, kwargs in routes:
            for method in ("get", "post"):
                with self.subTest(name=name, method=method):
                    url = reverse(name, kwargs=kwargs)
                    response = getattr(self.client, method)(url)
                    self.assertEqual(response.status_code, 404)

    def test_non_admin_can_read_details(self):
        self.login()
        for name, obj in [
            ("dashboard:phases:phase_Detail", self.phase),
            ("dashboard:activities:activity_Detail", self.activities[0]),
            ("dashboard:tasks:task_detail", self.tasks[0]),
        ]:
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=[obj.pk]))
                self.assertEqual(response.status_code, 200)

    def test_admin_deletes_after_confirmation(self):
        self.login(admin=True)
        design = self.couch["process_design"]
        for name, obj in self.deletions:
            with self.subTest(name=name):
                url = reverse(name, args=[obj.pk])
                self.assertContains(self.client.get(url), "csrfmiddlewaretoken")
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())
                self.client.post(url)
                self.assertFalse(type(obj).objects.filter(pk=obj.pk).exists())
                self.assertNotIn(obj.couch_id, design)

    def test_admin_moves_with_post_only(self):
        self.login(admin=True)
        for name, obj, model in self.moves:
            with self.subTest(name=name):
                url = reverse(name, args=[obj.pk])
                self.assertEqual(self.client.get(url).status_code, 405)
                self.assertEqual(model.objects.get(pk=obj.pk).order, 1)
                response = self.client.post(url, follow=True)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(model.objects.get(pk=obj.pk).order, 2)
                doc = self.couch["process_design"][obj.couch_id]
                self.assertEqual(doc["order"], 2)

    def test_move_buttons_send_a_valid_form(self):
        user = self.login(admin=True)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(user)
        for page, move in [
            (reverse("dashboard:phases:list"), "dashboard:phases:MoveDown"),
            (
                reverse("dashboard:phases:phase_Detail", args=[self.phase.pk]),
                "dashboard:activities:MoveDown",
            ),
            (
                reverse(
                    "dashboard:activities:activity_Detail",
                    args=[self.activities[0].pk],
                ),
                "dashboard:tasks:MoveDown",
            ),
        ]:
            with self.subTest(move=move):
                html = browser.get(page).content.decode()
                url_pattern = re.escape(reverse(move, args=[0])[:-1])
                action, token = re.search(
                    rf'<form action="({url_pattern}\d+)" method="post".*?'
                    r'csrfmiddlewaretoken" value="([^"]+)"',
                    html,
                    re.S,
                ).groups()
                self.assertEqual(browser.post(action).status_code, 403)
                response = browser.post(action, {"csrfmiddlewaretoken": token})
                self.assertEqual(response.status_code, 302)

    def test_admin_deletes_a_form_field(self):
        self.login(admin=True)
        url = reverse(
            "dashboard:form_builder:delete_form_field", args=[self.form_field.pk]
        )
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url)
        self.assertRedirects(
            response,
            reverse("dashboard:form_builder:update_form", args=[self.form_type.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(FormField.objects.exists())


class LanguageTests(ProjectTestCase):
    def choose(self, language, page):
        data = {"language": language, "next": page}
        return self.client.post(reverse("set_language"), data)

    def test_login_page(self):
        self.assertContains(self.client.get("/fr/"), 'data-language_code="en"')
        self.assertRedirects(self.choose("en", "/fr/"), "/en/")
        response = self.client.get("/en/")
        self.assertContains(response, '<html lang="en">')
        self.assertContains(response, "Log in")
        # the choice is remembered
        self.assertRedirects(self.client.get("/"), "/en/")
        self.assertRedirects(self.choose("fr", "/en/"), "/fr/")

    def test_same_page_with_its_filters(self):
        self.login()
        for _ in range(2):  # with and without a language already chosen
            self.assertRedirects(
                self.choose("en", "/fr/tasks/?q=a&phase=1"),
                "/en/tasks/?q=a&phase=1",
            )
        self.assertRedirects(self.choose("fr", "/en/phases/"), "/fr/phases/")

    def test_other_site_or_unknown_language(self):
        response = self.choose("en", "https://exemple.org/fr/")
        self.assertEqual(response.url, "/")
        self.assertEqual(self.choose("xx", "/fr/").url, "/fr/")


class LogoutTests(ProjectTestCase):
    def test_logout_button(self):
        self.login(admin=True)
        page = self.client.get("/fr/phases/")
        self.assertContains(page, '<form method="post" action="/fr/logout/">')
        self.client.post("/fr/logout/")
        self.assertNotIn("_auth_user_id", self.client.session)


class EveryPageTests(ProjectTestCase):
    def test_every_page_opens_for_an_administrator(self):
        self.create_process()
        self.create_facilitator()
        for id, level, parent in [
            ("1", None, None),
            ("2", "département", "1"),
            ("3", "commune", "2"),
        ]:
            self.couch["administrative_levels"].create_document(
                {
                    "type": "administrative_level",
                    "administrative_id": id,
                    "name": f"L{id}",
                    "administrative_level": level,
                    "parent_id": parent,
                }
            )
        self.admin = self.login(admin=True)
        objects = {
            "projects": self.project,
            "phases": self.phase,
            "activities": self.activities[0],
            "tasks": self.tasks[0],
            "form_builder": self.form_type,
            "facilitators": Facilitator.objects.get(),
            "accounts": self.admin,
            "maintenance": runs.start_trial(
                COMMANDS["verifier-donnees"], self.admin, {}
            ),
        }
        version = FormVersion.objects.create(
            task=self.tasks[0], content='{"form": [], "files": []}'
        )
        self.client.copy()
        self.client.copy = None
        objects["checks"] = AgentTask.objects.create(
            agent=objects["facilitators"],
            task=self.tasks[0],
            version=version,
            level_id="3",
        )
        parents = {"create_activity": self.phase, "create_task": self.activities[0]}
        text = {
            "zones": "2",
            "maintenance": "completer-taches",
            "facilitators": objects["facilitators"].no_sql_db_name,
        }
        opened = 0
        for name, kwargs in dashboard_routes():
            _, app, page = name.split(":") if name.count(":") == 2 else (0, "", name)
            if "logout" in name or "Move" in page:
                continue
            if page in (
                "serve_minio_file",
                "delete_form_field",
                "import_agent",
                "step",
                "execute",
                "versions_cancel",
            ):
                continue
            for key, value in kwargs.items():
                obj = parents.get(page, objects.get(app))
                kwargs[key] = text[app] if value == "x" else obj.pk
            query = {}
            if page == "import_template":
                query = {"role": "FC"}
            with self.subTest(name=name):
                response = self.client.get(reverse(name, kwargs=kwargs), query, **AJAX)
                redirected = page in ("login", "bulk") or name.endswith("zones:detail")
                expected = 302 if redirected else 200
                self.assertEqual(response.status_code, expected)
                opened += 1
        self.assertGreater(opened, 35)


class IconTests(ProjectTestCase):
    def test_icon_without_a_page(self):
        response = self.client.get("/favicon.ico")
        self.assertRedirects(
            response, "/static/images/icon.ico", fetch_redirect_response=False
        )
        self.assertTrue(finders.find("images/icon.ico"))

    def test_icon_of_the_pages(self):
        for url in ("/fr/", "/fr/inconnu/"):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertIn('href="/static/images/icon.ico"', html)
