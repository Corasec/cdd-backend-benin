"""The photos are reduced when they are received, and an upload never fails for that."""

from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image

from tests.base import ProjectTestCase
from tests.fakes import MemoryStorage

ORIENTATION, DATE, GPS = 0x0112, 0x0132, 0x8825


def make_photo(size=(4080, 3060), format="PNG", mode="RGB", **options):
    # noise: a plain image would be tiny in PNG
    photo = Image.effect_noise((size[0] // 8, size[1] // 8), 60).resize(size)
    output = BytesIO()
    photo.convert(mode).save(output, format, **options)
    return output.getvalue()


class PhotoCompressionTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.facilitator = self.create_facilitator()

    def upload(self, content, name="photo.png"):
        """The end of the url given to the phone, and what is stored."""
        response = Client().post(
            "/attachments/upload-to-issue",
            {
                "no_sql_user": self.facilitator.no_sql_user,
                "no_sql_pass": self.facilitator.no_sql_pass,
                "file": SimpleUploadedFile(name, content),
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.json()), {"message", "fileUrl"})
        key = response.json()["fileUrl"].split("/bucket/")[1].split("?")[0]
        return key, MemoryStorage.files[key]

    def test_photo_of_the_app(self):
        content = make_photo()
        key, stored = self.upload(content)
        self.assertEqual(key, "proof_of_work/photo.jpg")
        self.assertLess(len(stored), len(content) / 5)
        photo = Image.open(BytesIO(stored))
        self.assertEqual((photo.format, photo.size), ("JPEG", (1600, 1200)))
        self.assertEqual(list(MemoryStorage.files), [key])

    def test_same_photo_sent_again(self):
        content = make_photo((2000, 1500))
        first, _ = self.upload(content)
        second, _ = self.upload(content)
        self.assertNotEqual(first, second)
        self.assertTrue(second.endswith(".jpg"))

    def test_direction_date_and_place_are_kept(self):
        exif = Image.Exif()
        exif[ORIENTATION] = 6
        exif[DATE] = "2024:04:19 10:26:21"
        exif.get_ifd(GPS)[1] = "N"
        content = make_photo((4000, 3000), "JPEG", exif=exif, quality=95)
        photo = Image.open(BytesIO(self.upload(content, "photo.jpeg")[1]))
        self.assertEqual(photo.size, (1200, 1600))
        self.assertNotIn(ORIENTATION, photo.getexif())
        self.assertEqual(photo.getexif()[DATE], "2024:04:19 10:26:21")
        self.assertEqual(photo.getexif().get_ifd(GPS)[1], "N")

    def test_transparent_parts_become_white(self):
        photo = Image.new("RGBA", (2000, 2000), (0, 0, 0, 0))
        photo.paste(Image.effect_noise((2000, 1000), 60).convert("RGBA"), (0, 1000))
        output = BytesIO()
        photo.save(output, "PNG")
        stored = Image.open(BytesIO(self.upload(output.getvalue())[1]))
        self.assertEqual(stored.getpixel((800, 100)), (255, 255, 255))

    def test_other_files_are_kept_as_received(self):
        small = make_photo((300, 200), "JPEG", quality=20)
        reduced = make_photo((1600, 1200), "JPEG", quality=77)
        for name, content in [
            ("PV.pdf", b"%PDF-1.7 ..."),
            ("PV.docx", b"PK\x03\x04 ..."),
            ("photo.heic", b"\x00\x00\x00\x18ftypheic"),
            ("petite.jpg", small),
            ("reduite.jpg", reduced),
            ("vide.pdf", b" "),
        ]:
            with self.subTest(name=name):
                key, stored = self.upload(content, name)
                self.assertEqual(key, f"proof_of_work/{name}")
                self.assertEqual(stored, content)

    def test_photo_that_cannot_be_reduced_is_kept(self):
        content = make_photo((2000, 1500))
        for reason, data, limit in [
            ("cut file", content[: len(content) // 2], 10**8),
            ("too large", content, 1000),
        ]:
            with (
                self.subTest(reason=reason),
                patch("attachments.images.MAX_PIXELS", limit),
                self.assertLogs("attachments.images", "WARNING"),
            ):
                key, stored = self.upload(data, f"{reason}.png")
                self.assertEqual(stored, data)
                self.assertTrue(key.endswith(".png"))
