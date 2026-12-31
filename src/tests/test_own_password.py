import json

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from dashboard.models import Change
from tests.base import ProjectTestCase

OLD, NEW = "Ancien-4821", "Zk4-tulipe"


class OwnPasswordTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.login()  # an account which can only read
        self.user.email = "lecteur@x.org"
        self.user.set_password(OLD)
        self.user.save()
        self.client.force_login(self.user)
        self.url = reverse("dashboard:authentication:my_password")

    def send(self, old=OLD, new=NEW, again=None):
        data = {
            "old_password": old,
            "new_password1": new,
            "new_password2": new if again is None else again,
        }
        return self.client.post(self.url, data)

    def assert_password(self, password):
        self.assertTrue(User.objects.get(pk=self.user.pk).check_password(password))

    def test_reader_changes_the_password_and_stays_connected(self):
        other = Client()
        other.force_login(self.user)
        page = self.client.get(reverse("dashboard:facilitators:list"))
        self.assertContains(page, self.url)

        response = self.send()
        page = self.client.get(response.url)
        self.assertContains(page, "Votre mot de passe est changé")
        self.assert_password(NEW)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(other.get(self.url).status_code, 302)

        login = {"username": "lecteur@x.org", "password": NEW}
        Client().post("/fr/", login)
        response = other.post("/fr/", login)
        self.assertEqual(response.status_code, 302)

    def test_history_without_the_password(self):
        self.send()
        change = Change.objects.get()
        self.assertEqual((change.user, change.kind), (self.user, "account"))
        self.assertEqual(json.dumps(change.values), '[["password", null, true]]')

    def test_refused(self):
        for case in [
            {"old": "faux"},
            {"again": "autre-chose"},
            {"new": "court"},
            {"new": "1234567890"},
            {"new": ""},
        ]:
            with self.subTest(case=case):
                self.assertEqual(self.send(**case).status_code, 200)
                self.assert_password(OLD)
        self.assertFalse(Change.objects.exists())

    def test_old_password_cannot_be_guessed(self):
        for _ in range(settings.LOGIN_LIMIT_FAILURES):
            self.send(old="faux")
        self.assertContains(self.send(), "Trop de tentatives")
        self.assert_password(OLD)

    def test_right_password_forgets_the_failures(self):
        for _ in range(settings.LOGIN_LIMIT_FAILURES - 1):
            self.send(old="faux")
        self.assertEqual(self.send().status_code, 302)
        self.send(old="faux")
        self.assertEqual(self.send(old=NEW, new=OLD).status_code, 302)

    def test_closed_to_the_others(self):
        self.user.groups.clear()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.send().status_code, 403)
        self.client.logout()
        self.assertEqual(self.send().status_code, 302)
        self.assert_password(OLD)
