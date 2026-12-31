import re

from django.contrib.auth.models import Group, User
from django.urls import resolve, reverse

from dashboard.models import Change
from tests.base import ProjectTestCase
from tests.test_access import AJAX, dashboard_routes
from tests.test_statistics import StatisticsTestCase

WRITING = re.compile(
    "create|update|delete|import|move|accounts|maintenance|history|versions", re.I
)
LIST_URL = "/fr/accounts/"


class RolesTests(StatisticsTestCase):
    def routes(self):
        objects = {
            "projects": self.project,
            "phases": self.phase,
            "activities": self.activities[0],
            "tasks": self.tasks[0],
        }
        for name, kwargs in dashboard_routes():
            app, page = name.split(":")[1:]
            if app == "authentication" or page == "serve_minio_file":
                continue
            text = "12" if app == "zones" else self.fc.no_sql_db_name
            for key, value in kwargs.items():
                kwargs[key] = (
                    text if value == "x" else getattr(objects.get(app), "pk", 1)
                )
            yield name, reverse(name, kwargs=kwargs)

    def test_account_without_role_sees_nothing(self):
        self.login(group=None)
        for name, url in self.routes():
            for method in (self.client.get, self.client.post):
                with self.subTest(name=name):
                    response = method(url, **AJAX)
                    self.assertContains(response, "pas accès", status_code=403)

    def test_old_groups_give_no_access(self):
        user = self.login(group=None)
        user.groups.add(Group.objects.create(name="Evaluator"))
        self.assertEqual(self.client.get("/fr/facilitators/").status_code, 403)

    def test_login_of_an_account_without_role_can_be_left(self):
        self.login(group=None)
        response = self.client.get("/fr/", follow=True)
        self.assertContains(response, "/fr/logout/", status_code=403)
        self.assertEqual(self.client.post("/fr/logout/").status_code, 302)

    def test_staff_reads_everything_and_finds_no_writing_link(self):
        self.login()
        opened = 0
        for name, url in self.routes():
            if WRITING.search(name):
                continue
            with self.subTest(name=name):
                response = self.client.get(url, follow=True, **AJAX)
                self.assertEqual(response.status_code, 200)
                opened += 1
                if name.endswith(":export"):
                    continue  # an Excel file
                html = response.content.decode()
                for link in re.findall(
                    r'(?:href|action|formaction)="(/fr/[^"?]*)', html
                ):
                    self.assertIsNone(WRITING.search(resolve(link).view_name), link)
        self.assertGreater(opened, 15)

    def test_staff_cannot_send_anything(self):
        self.login()
        for name, url in self.routes():
            with self.subTest(name=name):
                self.assertEqual(self.client.post(url, **AJAX).status_code, 404)


class AccountsTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.login(admin=True)

    def data(self, **kwargs):
        return {
            "first_name": "Awa",
            "last_name": "N'DAH",
            "email": "awa@exemple.bj",
            "role": "Staff",
            "password": "Zk4-tulipe",
            "is_active": "on",
            **kwargs,
        }

    def create(self, **kwargs):
        return self.client.post(f"{LIST_URL}create/", self.data(**kwargs))

    def update(self, user, **kwargs):
        return self.client.post(f"{LIST_URL}{user.pk}/update/", self.data(**kwargs))

    def web_login(self, password, email="awa@exemple.bj"):
        self.client.logout()
        data = {"username": email, "password": password}
        return self.client.post("/fr/", data).status_code == 302

    def test_new_account_can_log_in_and_read(self):
        self.assertRedirects(self.create(), LIST_URL)
        user = User.objects.get(email="awa@exemple.bj")
        self.assertTrue(user.check_password("Zk4-tulipe"))
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertTrue(self.web_login("Zk4-tulipe"))
        self.assertEqual(self.client.get("/fr/projects/").status_code, 200)
        self.assertEqual(self.client.get(LIST_URL).status_code, 404)

    def test_errors(self):
        self.create()
        self.assertContains(self.create(email="AWA@exemple.bj"), "déjà cet e-mail")
        self.assertEqual(self.create(email="b@b.bj", password="123").status_code, 200)
        self.assertEqual(self.create(email="").status_code, 200)
        self.assertEqual(User.objects.count(), 2)

    def test_change_role_password_and_access(self):
        self.create()
        user = User.objects.get(email="awa@exemple.bj")
        old_group = Group.objects.create(name="Evaluator")
        user.groups.add(old_group)
        self.update(user, role="Admin", password="")
        user.refresh_from_db()
        self.assertTrue(user.check_password("Zk4-tulipe"))
        names = set(user.groups.values_list("name", flat=True))
        self.assertEqual(names, {"Admin", "Evaluator"})
        self.update(user, role="", password="Zk4-rose-9")
        user.refresh_from_db()
        self.assertTrue(user.check_password("Zk4-rose-9"))
        self.assertEqual(list(user.groups.all()), [old_group])
        self.update(user, is_active="", password="")
        self.assertFalse(self.web_login("Zk4-rose-9"))

    def test_nobody_removes_their_own_access(self):
        self.update(self.admin, email="moi@exemple.bj", role="", is_active="")
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(self.admin.groups.filter(name="Admin").exists())
        # the session stays open after the change of password
        self.assertEqual(self.client.get(LIST_URL).status_code, 200)

    def test_superuser_account_is_protected(self):
        boss = User.objects.create_superuser("chef", "chef@exemple.bj", "Zk4-secret")
        self.assertEqual(self.update(boss, email="x@x.bj").status_code, 404)
        self.assertNotContains(
            self.client.get(LIST_URL), f"/fr/accounts/{boss.pk}/update/"
        )
        self.client.force_login(boss)
        self.update(self.admin, email="a@a.bj", role="Staff", is_superuser="on")
        self.admin = User.objects.get(pk=self.admin.pk)
        self.assertFalse(self.admin.is_superuser)
        self.assertEqual(self.admin.groups.get().name, "Staff")


class BulkAccountsTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.login(admin=True)
        self.users = [
            User.objects.create_user(f"u{i}", f"u{i}@exemple.bj", "x") for i in range(3)
        ]
        self.boss = User.objects.create_superuser("chef", "chef@exemple.bj", "x")

    def send(self, action, *users, **data):
        return self.client.post(
            f"{LIST_URL}bulk/",
            {"action": action, "accounts": [user.pk for user in users], **data},
            follow=True,
        )

    def groups(self):
        return [
            sorted(user.groups.values_list("name", flat=True)) for user in self.users
        ]

    def test_same_role_for_several_accounts(self):
        self.users[0].groups.add(Group.objects.create(name="Evaluator"))
        page = self.send("staff", *self.users[:2])
        self.assertContains(page, "Donner le rôle Consultation à 2 comptes ?")
        self.assertContains(page, "u1@exemple.bj")
        self.assertNotContains(page, "u2@exemple.bj")
        self.assertEqual(self.groups(), [["Evaluator"], [], []])
        page = self.send("staff", *self.users[:2], confirmed="1")
        self.assertContains(page, "2 comptes modifiés.")
        self.assertEqual(self.groups(), [["Evaluator", "Staff"], ["Staff"], []])
        self.send("admin", self.users[1], confirmed="1")
        self.assertEqual(self.groups(), [["Evaluator", "Staff"], ["Admin"], []])
        self.send("none", *self.users, confirmed="1")
        self.assertEqual(self.groups(), [["Evaluator"], [], []])
        self.assertEqual(Change.objects.filter(kind="account").count(), 5)

    def test_deletion(self):
        Change.objects.create(
            user=self.users[0], user_name="u0", action="update", kind="agent"
        )
        page = self.send("delete", *self.users[:2])
        self.assertContains(page, "Supprimer définitivement 2 comptes ?")
        self.assertEqual(User.objects.count(), 5)
        page = self.send("delete", *self.users[:2], confirmed="1")
        self.assertContains(page, "2 comptes supprimés.")
        self.assertEqual(User.objects.count(), 3)
        self.assertEqual(Change.objects.filter(action="delete").count(), 2)
        self.assertTrue(Change.objects.filter(user=None, user_name="u0").exists())

    def test_protected_accounts(self):
        for action, users, text in [
            ("delete", [self.admin, self.users[0]], "ne peut pas être modifié"),
            ("delete", [self.boss], "ne peut pas être modifié"),
            ("delete", [], "Cochez au moins un compte"),
            ("", [self.users[0]], "Choisissez une action"),
        ]:
            with self.subTest(action=action, users=users):
                page = self.send(action, *users, confirmed="1")
                self.assertContains(page, text)
        self.client.force_login(self.boss)
        page = self.send("staff", self.boss, confirmed="1")
        self.assertContains(page, "ne peut pas être modifié")
        other = User.objects.create_superuser("chef2", "chef2@exemple.bj", "x")
        page = self.send("staff", other, self.users[0], confirmed="1")
        self.assertContains(page, "administrateur principal ne change pas")
        self.assertEqual(self.groups(), [[], [], []])
        self.assertEqual(User.objects.count(), 6)
        self.send("delete", other, confirmed="1")
        self.assertEqual(User.objects.count(), 5)

    def test_boxes_of_the_list(self):
        page = self.client.get(LIST_URL)
        self.assertContains(page, 'name="accounts"', count=3)
        self.assertContains(page, "data-no-access>", count=3)
