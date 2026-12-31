import base64
from datetime import date, datetime, timedelta
from unittest import mock

from django.db import DatabaseError
from django.urls import reverse

from authentication import activity
from authentication.models import AgentActivity
from dashboard.activity import Activity, Month, bars
from dashboard.statistics import AgentTask
from tests.base import ProjectTestCase

LOGIN_URL = "/authentication/obtain-auth-credentials/"
OPENED_URL = "/authentication/app-opened/"


def task(completed_date, last_updated=None):
    return AgentTask(
        1, "13", bool(completed_date), completed_date, last_updated or completed_date
    )


class RecordTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.agent = self.create_facilitator()

    def login(self, **headers):
        data = {"username": "AGENT_Test", "password": "mot-de-passe"}
        return self.client.post(LOGIN_URL, data, "application/json", **headers)

    def opened(self, data, user=None, password=None):
        user = user or self.agent.no_sql_user
        credentials = f"{user}:{password or self.agent.no_sql_pass}".encode()
        return self.client.post(
            OPENED_URL,
            data,
            "application/json",
            HTTP_AUTHORIZATION="Basic " + base64.b64encode(credentials).decode(),
            HTTP_APP_VERSION="2.0.0",
        )

    def test_login_is_recorded_once_a_day(self):
        self.login()
        self.login()
        line = AgentActivity.objects.get()
        self.assertEqual(
            (line.facilitator, line.day, line.kind, line.app_version),
            (self.agent, activity.local_today(), "login", ""),
        )

    def test_failed_login_is_not_recorded(self):
        self.client.post(LOGIN_URL, {"username": "AGENT_Test", "password": "faux"})
        self.assertFalse(AgentActivity.objects.exists())

    def test_login_works_when_the_activity_cannot_be_saved(self):
        with mock.patch.object(
            AgentActivity.objects, "update_or_create", side_effect=DatabaseError
        ):
            with self.assertLogs("authentication.activity", "ERROR"):
                response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["no_sql_user"], self.agent.no_sql_user)

    def test_day_is_the_one_of_benin(self):
        with mock.patch("django.utils.timezone.now") as now:
            now.return_value = datetime.fromisoformat("2026-12-31T23:30:00+00:00")
            self.assertEqual(activity.local_today(), date(2027, 1, 1))

    def test_openings_even_offline(self):
        today = activity.local_today()
        days = [today, today - timedelta(days=3), today + timedelta(days=30)]
        response = self.opened({"days": [str(day) for day in days]})
        self.assertEqual(response.status_code, 204)
        lines = AgentActivity.objects.order_by("day")
        self.assertEqual([line.day for line in lines], [days[1], days[0]])
        self.assertEqual({(x.kind, x.app_version) for x in lines}, {("open", "2.0.0")})

    def test_opening_today_by_default(self):
        self.assertEqual(self.opened({}).status_code, 204)
        self.assertEqual(AgentActivity.objects.get().day, activity.local_today())

    def test_opening_needs_the_credentials_of_an_active_agent(self):
        self.assertEqual(self.client.post(OPENED_URL).status_code, 401)
        self.assertEqual(self.opened({}, password="faux").status_code, 401)
        self.assertEqual(self.opened({}, user="0").status_code, 401)
        self.agent.active = False
        self.agent.simple_save()
        self.assertEqual(self.opened({}).status_code, 401)
        self.assertEqual(self.opened({"days": ["hier"]}).status_code, 401)
        self.assertFalse(AgentActivity.objects.exists())


class ActivityTests(ProjectTestCase):
    def test_completed_tasks_stay_in_the_month_of_their_completion(self):
        result = Activity([task(datetime(2025, 9, 5, 8, 3), datetime(2025, 10, 2, 9))])
        self.assertEqual(
            result.months,
            {date(2025, 9, 1): Month(1, 1), date(2025, 10, 1): Month(0, 1)},
        )
        self.assertEqual(result.last_work, datetime(2025, 10, 2, 9))

    def test_a_connection_alone_is_an_activity(self):
        result = Activity([], {date(2025, 11, 4), date(2025, 11, 9)})
        self.assertEqual(result.months, {date(2025, 11, 1): Month(0, 2)})
        self.assertEqual(result.last_day, date(2025, 11, 9))
        self.assertIsNone(result.last_work)

    def test_a_day_counts_once(self):
        tasks = [task(datetime(2025, 9, 5, 8)), task(datetime(2025, 9, 5, 17))]
        result = Activity(tasks, {date(2025, 9, 5)})
        self.assertEqual(result.months, {date(2025, 9, 1): Month(2, 1)})

    def test_last_months_include_the_empty_ones(self):
        result = Activity([task(datetime(2025, 12, 5, 8)), task(datetime(2024, 1, 5))])
        months = result.last_months(3, today=date(2026, 1, 15))
        self.assertEqual(
            months,
            [
                (date(2025, 11, 1), Month(0, 0)),
                (date(2025, 12, 1), Month(1, 1)),
                (date(2026, 1, 1), Month(0, 0)),
            ],
        )
        chart = bars(months, "completed")
        self.assertEqual([bar["height"] for bar in chart["bars"]], [0, 100, 0])
        self.assertEqual([bar["label"] for bar in chart["bars"]], [False, True, False])

    def test_no_activity(self):
        result = Activity([task(None)])
        self.assertIsNone(result.last_day)
        self.assertEqual(bars(result.last_months(), "days")["highest"], 0)


class ActivityPagesTests(ProjectTestCase):
    def test_pages_show_a_connection_without_work(self):
        self.create_process()
        agent = self.create_facilitator()
        activity.record(agent, AgentActivity.LOGIN, days=[date(2026, 3, 9)])
        self.login()
        for name, args in [
            ("detail", [agent.no_sql_db_name]),
            ("facilitators_list", []),
        ]:
            url = reverse(f"dashboard:facilitators:{name}", args=args)
            data = {"state": "test"}  # its name makes it a test account
            self.assertContains(self.client.get(url, data), "09/03/2026")
        url = reverse("dashboard:facilitators:detail", args=[agent.no_sql_db_name])
        response = self.client.get(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertContains(response, "Mars 2026")
