"""Reduces the photos received from the phones before they are stored.

The app 1.0.0 sends its photos in full size, as PNG: several MB each.
"""

import logging
import posixpath
from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

FORMATS = ("JPEG", "PNG", "WEBP", "BMP")
MAX_SIDE = 1600  # a handwritten page is still readable
QUALITY = 75
# a photo already reduced would lose quality for nothing
MIN_GAIN = 0.8
# a decoded photo takes 3 or 4 bytes by pixel in memory
MAX_PIXELS = 64_000_000


def compress(file):
    """The photo as a smaller JPEG, or `file` itself: other type, or nothing to gain.

    An agent must always be able to send a file: an error never stops the upload.
    """
    try:
        content = get_smaller_jpeg(file)
    except UnidentifiedImageError:
        content = None  # PDF, Word, HEIC...
    except Exception:
        logger.exception("Photo not compressed, kept as received")
        content = None
    file.seek(0)
    if content is None:
        return file
    return ContentFile(content, name=posixpath.splitext(file.name)[0] + ".jpg")


def get_smaller_jpeg(file):
    file.seek(0)
    with Image.open(file, formats=FORMATS) as image:
        # a JPEG is reduced while it is read, without its full size in memory
        image.draft("RGB", (MAX_SIDE, MAX_SIDE))
        if image.width * image.height > MAX_PIXELS:
            logger.warning("Photo too large to be compressed: %sx%s", *image.size)
            return None
        if image.format in ("PNG", "WEBP") and getattr(image, "n_frames", 1) > 1:
            return None
        # a phone saves the photo lying down, with the direction to display it
        photo = ImageOps.exif_transpose(image)
    exif = photo.getexif()  # date and place of the photo
    photo.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    if photo.has_transparency_data:
        photo = photo.convert("RGBA")
        page = Image.new("RGBA", photo.size, "white")
        photo = Image.alpha_composite(page, photo)
    output = BytesIO()
    photo.convert("RGB").save(output, "JPEG", quality=QUALITY, optimize=True, exif=exif)
    content = output.getvalue()
    return content if len(content) < file.size * MIN_GAIN else None
