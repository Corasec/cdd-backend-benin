from io import BytesIO
from unittest import mock

from botocore.exceptions import EndpointConnectionError
from django.test import SimpleTestCase
from django.urls import reverse
from PIL import Image

from attachments.utils import get_proof_of_work_key
from dashboard.templatetags.custom_tags import file_uri
from tests.base import ProjectTestCase
from tests.fakes import MemoryStorage


class ProofOfWorkKeyTests(SimpleTestCase):
    def test_key(self):
        for url, key in [
            ("https://s.example/bucket/proof_of_work/a.jpg", "proof_of_work/a.jpg"),
            (
                "http://1.2.3.4:9000/b/proof_of_work/a.jpg?X-Amz=1",
                "proof_of_work/a.jpg",
            ),
            (
                "https://s.example/b/proof_of_work/PV%20r%C3%A9union.pdf",
                "proof_of_work/PV réunion.pdf",
            ),
            ("https://s.example/bucket/other/a.jpg", None),
            ("https://s.example/bucket/proof_of_work/", None),
            ("https://s.example/proof_of_work/../secret.txt", None),
            ("https://s.example/proof_of_work/%2e%2e/secret.txt", None),
            ("http://127.0.0.1:5984/_all_dbs", None),
        ]:
            with self.subTest(url=url):
                self.assertEqual(get_proof_of_work_key(url), key)


class FileUriTests(SimpleTestCase):
    def test_server_and_signature_are_not_shown(self):
        for uri, expected in [
            (
                "http://1.2.3.4:9000/b/proof_of_work/PV%20r%C3%A9union.pdf?X-Amz=1",
                "proof_of_work/PV%20r%C3%A9union.pdf",
            ),
            ("file:///data/photo.jpg", "file:///data/photo.jpg"),
            (
                "https://s.example/b/proof_of_work/",
                "https://s.example/b/proof_of_work/",
            ),
            (None, ""),
        ]:
            with self.subTest(uri=uri):
                self.assertEqual(file_uri({"attachment": {"uri": uri}}), expected)
        self.assertEqual(file_uri({"attachment": None}), "")


class ServeProofOfWorkTests(ProjectTestCase):
    def get(self, file_url, **params):
        return self.client.get(
            reverse(
                "dashboard:facilitators:serve_minio_file",
                kwargs={"file_path": file_url},
            ),
            params,
        )

    def setUp(self):
        super().setUp()
        self.login()

    def test_serves_images_and_pdf_inline(self):
        for name, content_type in [
            ("photo.jpg", "image/jpeg"),
            ("PHOTO2.JPG", "image/jpeg"),
            ("PV réunion.pdf", "application/pdf"),
            ("photo.webp", "image/webp"),
        ]:
            with self.subTest(name=name):
                MemoryStorage.files[f"proof_of_work/{name}"] = b"contenu"
                response = self.get(f"https://s.example/bucket/proof_of_work/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), b"contenu")
                self.assertEqual(response["Content-Type"], content_type)
                self.assertTrue(response["Content-Disposition"].startswith("inline"))

    def test_short_link_of_the_pages_opens_the_same_file(self):
        for name, saved in [
            ("photo.jpg", "photo.jpg"),
            ("PV réunion.pdf", "PV%20r%C3%A9union.pdf"),
            ("50 % #1.jpg", "50%20%25%20%231.jpg"),
        ]:
            with self.subTest(name=name):
                MemoryStorage.files[f"proof_of_work/{name}"] = name.encode()
                uri = f"http://1.2.3.4:9000/b/proof_of_work/{saved}?X-Amz=1"
                for link in (uri.split("?")[0], file_uri({"attachment": {"uri": uri}})):
                    response = self.get(link)
                    self.assertEqual(response.status_code, 200)
                    content = b"".join(response.streaming_content)
                    self.assertEqual(content, name.encode())

    def test_thumbnail(self):
        output = BytesIO()
        Image.effect_noise((2000, 1500), 60).convert("RGB").save(output, "PNG")
        original = output.getvalue()
        MemoryStorage.files["proof_of_work/a.png"] = original
        response = self.get("proof_of_work/a.png", small=1)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (480, 360))
        self.assertIn("private", response["Cache-Control"])
        self.assertEqual(MemoryStorage.files["proof_of_work/a.png"], original)
        # the second time, the storage is not read
        with mock.patch.object(MemoryStorage, "_open", side_effect=AssertionError):
            again = self.get("proof_of_work/a.png", small=1)
        self.assertEqual(again.content, response.content)
        full = self.get("proof_of_work/a.png")
        self.assertEqual(b"".join(full.streaming_content), original)

    def test_no_thumbnail_possible(self):
        for name in ("bad.jpg", "PV.pdf"):
            with self.subTest(name=name):
                MemoryStorage.files[f"proof_of_work/{name}"] = b"contenu"
                response = self.get(f"proof_of_work/{name}", small=1)
                self.assertEqual(b"".join(response.streaming_content), b"contenu")
        self.assertEqual(self.get("proof_of_work/no.jpg", small=1).status_code, 404)
        self.client.logout()
        self.assertEqual(self.get("proof_of_work/bad.jpg", small=1).status_code, 302)

    def test_other_files_are_downloaded(self):
        for name in ("page.html", "image.svg"):
            with self.subTest(name=name):
                MemoryStorage.files[f"proof_of_work/{name}"] = b"<script></script>"
                response = self.get(f"https://s.example/bucket/proof_of_work/{name}")
                self.assertEqual(response["Content-Type"], "application/octet-stream")
                self.assertTrue(
                    response["Content-Disposition"].startswith("attachment")
                )

    def test_never_contacts_the_host_of_the_url(self):
        with mock.patch("socket.socket.connect", side_effect=AssertionError):
            for url in (
                "http://127.0.0.1:5984/_all_dbs",
                "http://127.0.0.1/proof_of_work/absent.jpg",
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.get(url).status_code, 404)

    def test_storage_failure(self):
        error = EndpointConnectionError(endpoint_url="http://storage.invalid")
        with mock.patch.object(MemoryStorage, "_open", side_effect=error):
            with self.assertLogs("dashboard.facilitators.views", "ERROR"):
                response = self.get("https://s.example/b/proof_of_work/a.jpg")
        self.assertEqual(response.status_code, 502)
