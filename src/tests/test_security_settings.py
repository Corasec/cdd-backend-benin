import time
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import Client

from authentication.login_limit import BLOCKED_MESSAGE
from tests.base import ProjectTestCase

SITE = "cdd.coso.gouv.bj"
LOGIN_URL = "/authentication/obtain-auth-credentials/"


class HostAndCookieTests(ProjectTestCase):
    def test_only_known_hosts_are_accepted(self):
        for host, status in (
            (SITE, 200),
            ("127.0.0.1:9000", 200),
            ("localhost:9000", 200),
            ("autre-site.example", 400),
        ):
            with self.subTest(host):
                response = self.client.get("/fr/", HTTP_HOST=host)
                self.assertEqual(response.status_code, status)

    def test_no_proxy_may_keep_a_page(self):
        self.login(admin=True)
        for url in ("/fr/checks/", "/fr/projects/", "/fr/page-absente/"):
            with self.subTest(url):
                rule = self.client.get(url)["Cache-Control"]
                self.assertEqual(rule, "no-store, private")

    def test_login_like_a_browser(self):
        User.objects.create_user("agent", "agent@test.bj", "mot-de-passe")
        browser = Client(enforce_csrf_checks=True, HTTP_HOST=SITE)
        browser.get("/fr/", secure=True)
        data = {
            "username": "agent@test.bj",
            "password": "mot-de-passe",
            "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
        }
        refused = browser.post(
            "/fr/", data, secure=True, HTTP_ORIGIN="https://autre-site.example"
        )
        self.assertEqual(refused.status_code, 403)
        response = browser.post(
            "/fr/", data, secure=True, HTTP_ORIGIN=f"https://{SITE}"
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(browser.cookies["sessionid"]["secure"])
        self.assertTrue(browser.cookies["csrftoken"]["secure"])


class LoginLimitTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_facilitator()
        self.user = User.objects.create_user("agent", "agent@test.bj", "mot-de-passe")

    def mobile(self, password, username="AGENT_Test"):
        return self.client.post(
            LOGIN_URL,
            {"username": username, "password": password},
            content_type="application/json",
        )

    def web(self, password, email="agent@test.bj"):
        return self.client.post("/fr/", {"username": email, "password": password})

    def fail(self, login, times=settings.LOGIN_LIMIT_FAILURES):
        for _ in range(times):
            login("faux")

    def test_mobile_account_is_blocked_then_released(self):
        self.fail(self.mobile)
        response = self.mobile("mot-de-passe")
        self.assertEqual(response.status_code, 400)
        # the app 1.0.0 displays this message
        self.assertEqual(response.json(), {"non_field_errors": [BLOCKED_MESSAGE]})
        later = time.time() + settings.LOGIN_LIMIT_PERIOD + 1
        with mock.patch("time.time", return_value=later):
            self.assertEqual(self.mobile("mot-de-passe").status_code, 200)

    def test_other_agents_are_not_blocked(self):
        self.create_facilitator(
            username="AUTRE", code="c2", no_sql_user="2", no_sql_db_name="facilitator_2"
        )
        self.fail(self.mobile)
        self.assertEqual(self.mobile("mot-de-passe", "AUTRE").status_code, 200)

    def test_success_resets_the_failures(self):
        for login, ok in ((self.mobile, 200), (self.web, 302)):
            self.fail(login, settings.LOGIN_LIMIT_FAILURES - 1)
            self.assertEqual(login("mot-de-passe").status_code, ok)
            self.client.logout()
            self.fail(login, settings.LOGIN_LIMIT_FAILURES - 1)
            self.assertEqual(login("mot-de-passe").status_code, ok)
            self.client.logout()

    def test_dashboard_account_is_blocked_with_a_message(self):
        self.fail(self.web)
        response = self.web("mot-de-passe", "AGENT@test.bj")
        self.assertContains(response, BLOCKED_MESSAGE)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_django_admin_shares_the_limit(self):
        self.user.is_staff = True
        self.user.save()
        self.fail(self.web)
        self.client.post(
            "/fr/admin/login/", {"username": "agent", "password": "mot-de-passe"}
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_existing_sessions_stay_valid(self):
        self.user.groups.add(Group.objects.get(name="Staff"))
        self.client.force_login(self.user)
        self.fail(self.web)
        self.assertEqual(
            self.client.session["_auth_user_backend"],
            "django.contrib.auth.backends.ModelBackend",
        )
        self.assertEqual(self.client.get("/fr/", follow=True).status_code, 200)
