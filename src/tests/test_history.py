import json
from datetime import datetime, timezone
from unittest import mock

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.urls import reverse

from authentication.models import Facilitator
from dashboard.models import Change
from fieldwork.models import AgentTask
from process_manager.models import Phase
from tests.test_agent_pages import AgentPagesTestCase
from tests.test_maintenance import MaintenanceTestCase

PASSWORD = "Zk4-tulipe"


class HistoryTestCase(AgentPagesTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])

    def last(self, count=1):
        """The only lines saved, as (action, kind, name, {field: (before, after)})."""
        self.assertEqual(Change.objects.count(), count)
        change = Change.objects.first()
        self.assertEqual(change.user, self.user)
        values = {field: (old, new) for field, old, new in change.values}
        return change.action, change.kind, change.object_name, values

    def results(self, status=200, **params):
        response = self.client.get(
            reverse("dashboard:history:results"),
            params,
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(response.status_code, status)
        return response


class AgentHistoryTests(HistoryTestCase):
    def test_creation(self):
        self.create()
        action, kind, name, values = self.last()
        self.assertEqual((action, kind, name), ("create", "agent", "NDAH_A"))
        self.assertEqual(values["name"], (None, "N'DAH Awa"))
        self.assertIn("GAH", values["levels_added"][1])

    def test_update_gives_the_differences_only(self):
        self.create()
        agent = Facilitator.objects.get(username="NDAH_A")
        self.update(agent, ["10", "11", "12", "13", "15"], phone="96 11 11 11")
        action, _, _, values = self.last(2)
        self.assertEqual(action, "update")
        self.assertEqual(
            values,
            {
                "phone": ("97 00 00 00", "96 11 11 11"),
                "levels_added": (None, "SANSI"),
                "levels_removed": ("TASSO", None),
            },
        )

    def test_nothing_is_saved_without_a_change(self):
        self.create()
        agent = Facilitator.objects.get(username="NDAH_A")
        same = ["10", "11", "12", "13", "14"]
        self.assertEqual(self.update(agent, same).status_code, 302)
        self.last(1)
        self.assertEqual(self.update(agent, same, name="").status_code, 200)
        self.last(1)

    def test_password_is_never_saved(self):
        self.create()
        agent = Facilitator.objects.get(username="NDAH_A")
        password = {"password1": PASSWORD, "password2": PASSWORD}
        self.update(agent, ["10", "11", "12", "13", "14"], **password)
        self.assertEqual(self.last(2)[3], {"password": (None, True)})
        agent.refresh_from_db()
        saved = json.dumps(list(Change.objects.values("object_name", "values")))
        for secret in (PASSWORD, agent.password, agent.no_sql_pass):
            self.assertNotIn(secret, saved)
        self.assertNotIn(PASSWORD, self.results().content.decode())

    def test_change_is_kept_when_the_history_fails(self):
        with mock.patch.object(Change.objects, "create", side_effect=DatabaseError):
            with self.assertLogs("dashboard.history", "ERROR"):
                self.assertEqual(self.create().status_code, 302)
        self.assertTrue(Facilitator.objects.filter(username="NDAH_A").exists())
        with mock.patch("dashboard.history.record.get_agent_doc", side_effect=OSError):
            with self.assertLogs("dashboard.history", "ERROR"):
                self.assertEqual(self.create(username="B").status_code, 302)
        self.assertEqual(self.last(), ("create", "agent", "B", {}))


class AccountHistoryTests(HistoryTestCase):
    def send(self, page, *args, **kwargs):
        data = {
            "first_name": "Awa",
            "last_name": "B",
            "email": "awa@x.org",
            "role": "Staff",
            "password": "",
            "is_active": "on",
        }
        url = reverse(f"dashboard:accounts:{page}", args=args)
        response = self.client.post(url, {**data, **kwargs})
        self.assertEqual(response.status_code, 302)

    def test_account(self):
        self.send("create", password=PASSWORD)
        action, kind, name, values = self.last()
        self.assertEqual((action, kind, name), ("create", "account", "awa@x.org"))
        self.assertEqual(values["access"], (None, "Staff"))
        self.assertNotIn("password", values)

        account = User.objects.get(email="awa@x.org")
        self.send("update", account.pk, role="Admin", password=PASSWORD + "2")
        values = self.last(2)[3]
        self.assertEqual(
            values, {"access": ("Staff", "Admin"), "password": (None, True)}
        )
        self.assertNotIn(PASSWORD, json.dumps(Change.objects.first().values))
        self.assertContains(self.results(), "Administrateur")


class ProcessHistoryTests(HistoryTestCase):
    def post(self, page, pk, **data):
        response = self.client.post(reverse(f"dashboard:{page}", args=[pk]), data)
        self.assertEqual(response.status_code, 302)

    def test_phase(self):
        name = self.phase.name
        url = reverse("dashboard:phases:create")
        self.client.post(url, {"name": "Suite", "description": "d"})
        self.assertEqual(self.last()[:3], ("create", "phase", "Suite"))
        self.post("phases:update", self.phase.pk, name="Début", description="d")
        self.assertEqual(
            self.last(2), ("update", "phase", "Début", {"name": (name, "Début")})
        )
        self.post("phases:update", self.phase.pk, name="Début", description="d")
        self.last(2)  # nothing changed

        # an agent has worked on its tasks
        self.post("phases:delete", self.phase.pk)
        self.assertTrue(Phase.objects.filter(pk=self.phase.pk).exists())
        self.last(2)

        self.client.copy = None
        AgentTask.objects.all().delete()
        self.post("phases:delete", self.phase.pk)
        action, kind, name, values = self.last(3)
        self.assertEqual((action, kind, name), ("delete", "phase", "Début"))
        self.assertEqual(
            (values["activities"][0], values["tasks"][0]),
            (len(self.activities), len(self.tasks)),
        )
        self.assertEqual(Change.objects.first().object_id, str(self.phase.pk))
        self.assertFalse(Phase.objects.filter(pk=self.phase.pk).exists())

    def test_move(self):
        phases = list(Phase.objects.order_by("order"))
        self.post("phases:MoveDown", phases[0].pk)
        action, _, _, values = self.last()
        self.assertEqual(action, "move")
        self.assertEqual(values, {"order": (phases[0].order, phases[1].order)})
        self.post("phases:MoveDown", phases[0].pk)  # already the last one
        self.last(1)


class RunHistoryTests(MaintenanceTestCase):
    def test_only_executions(self):
        trial = self.try_("completer-taches", agents=[self.fc2.pk])
        self.assertFalse(Change.objects.exists())
        run = self.finish(self.execute(trial))
        change = Change.objects.get()
        self.assertEqual((change.action, change.object_id), ("run", str(run.pk)))
        page = self.client.get(
            reverse("dashboard:history:results"),
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertContains(page, "Compléter les tâches")
        self.assertContains(page, reverse("dashboard:maintenance:run", args=[run.pk]))


class HistoryPageTests(HistoryTestCase):
    def setUp(self):
        super().setUp()
        other = User.objects.create_user("other", first_name="Zoé")
        for user, kind, name, moment in [
            # 23:30 UTC is already the next day in Benin
            (self.user, "agent", "ALI_A", datetime(2026, 3, 1, 23, 30)),
            (other, "phase", "Préparation", datetime(2026, 3, 2, 12)),
            (other, "agent", "BIO_B", datetime(2026, 3, 3, 23, 30)),
        ]:
            change = Change.objects.create(
                user=user,
                user_name=user.first_name or user.username,
                action="update",
                kind=kind,
                object_name=name,
                values=[["active", True, False], ["name", "<b>", "x"]],
            )
            moment = moment.replace(tzinfo=timezone.utc)
            Change.objects.filter(pk=change.pk).update(created_at=moment)
        self.other = other

    def names(self, **params):
        return [c.object_name for c in self.results(**params).context["page"]]

    def test_filters(self):
        for params, expected in [
            ({}, ["BIO_B", "Préparation", "ALI_A"]),
            ({"user": self.other.pk}, ["BIO_B", "Préparation"]),
            ({"kind": "agent"}, ["BIO_B", "ALI_A"]),
            ({"q": "bio"}, ["BIO_B"]),
            ({"start": "2026-03-02", "end": "2026-03-02"}, ["Préparation", "ALI_A"]),
            ({"end": "2026-03-01"}, []),
            ({"kind": "agent", "user": self.other.pk}, ["BIO_B"]),
        ]:
            with self.subTest(params=params):
                self.assertEqual(self.names(**params), expected)
        self.results(status=404, start="x")
        self.results(status=404, user="999")

    def test_values_are_readable_and_escaped(self):
        response = self.results()
        self.assertContains(response, "<del>Oui</del> → Non")
        self.assertContains(response, "<del>&lt;b&gt;</del>")
        self.assertContains(response, "02/03/2026 00:30")

    def test_line_survives_the_deletion_of_the_account(self):
        self.other.delete()
        self.assertContains(self.results(), "Zoé")

    def test_for_administrators_only(self):
        self.client.logout()
        self.login()
        for name in ("list", "results"):
            url = reverse(f"dashboard:history:{name}")
            response = self.client.get(
                url, headers={"X-Requested-With": "XMLHttpRequest"}
            )
            self.assertEqual(response.status_code, 404)
        page = self.client.get(reverse("dashboard:facilitators:list"))
        self.assertNotContains(page, reverse("dashboard:history:list"))
