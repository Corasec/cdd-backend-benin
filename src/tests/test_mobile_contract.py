"""What the mobile app 1.0.0, still used in the field, expects from the server.

Urls are written in full on purpose: they are compiled in the installed app.
"""

import io
from contextlib import redirect_stdout

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from tests.base import ProjectTestCase
from tests.fakes import MemoryStorage

LOGIN_URL = "/authentication/obtain-auth-credentials/"
UPLOAD_URL = "/attachments/upload-to-issue"


class LoginTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.facilitator = self.create_facilitator()
        self.app = Client(enforce_csrf_checks=True)

    def post(self, username, password):
        return self.app.post(
            LOGIN_URL,
            {"username": username, "password": password},
            content_type="application/json",
        )

    def test_returns_the_couchdb_credentials(self):
        response = self.post("AGENT_Test", "mot-de-passe")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "no_sql_user": self.facilitator.no_sql_user,
                "no_sql_pass": self.facilitator.no_sql_pass,
                "no_sql_db_name": self.facilitator.no_sql_db_name,
            },
        )

    def test_error_is_a_list_in_non_field_errors(self):
        response = self.post("AGENT_Test", "faux")
        self.assertEqual(response.status_code, 400)
        self.assertIsInstance(response.json()["non_field_errors"][0], str)

    def test_inactive_facilitator_is_refused(self):
        self.create_facilitator(
            username="INACTIF",
            active=False,
            code="c2",
            no_sql_user="2",
            no_sql_db_name="facilitator_2",
        )
        self.assertEqual(self.post("INACTIF", "mot-de-passe").status_code, 400)


class UploadTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.facilitator = self.create_facilitator()
        self.app = Client(enforce_csrf_checks=True)

    def upload(self, content=b"photo", name="photo.jpg", **credentials):
        # the app sends the whole login response with the file
        data = {
            "no_sql_user": self.facilitator.no_sql_user,
            "no_sql_pass": self.facilitator.no_sql_pass,
            "no_sql_db_name": self.facilitator.no_sql_db_name,
            **credentials,
        }
        return self.app.post(
            UPLOAD_URL, {**data, "file": SimpleUploadedFile(name, content)}
        )

    def test_returns_the_url_of_the_saved_file(self):
        response = self.upload()
        self.assertEqual(response.status_code, 201)
        self.assertIn("/proof_of_work/photo.jpg", response.json()["fileUrl"])
        self.assertEqual(MemoryStorage.files, {"proof_of_work/photo.jpg": b"photo"})

    def test_file_with_an_existing_name_is_kept_under_another_name(self):
        first = self.upload(b"un").json()["fileUrl"]
        response = self.upload(b"deux")
        self.assertEqual(response.status_code, 201)
        second = response.json()["fileUrl"]
        self.assertNotEqual(first, second)
        self.assertIn(".jpg", second)
        self.assertEqual(sorted(MemoryStorage.files.values()), [b"deux", b"un"])
        self.assertEqual(MemoryStorage.files["proof_of_work/photo.jpg"], b"un")

    def test_wrong_credentials_are_refused(self):
        self.assertEqual(self.upload(no_sql_pass="faux").status_code, 400)
        self.assertEqual(MemoryStorage.files, {})

    def test_credentials_are_not_written_to_the_logs(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.upload()
        self.assertNotIn(self.facilitator.no_sql_pass, output.getvalue())
