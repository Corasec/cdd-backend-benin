"""Reduces the photos received from the phones, and makes their thumbnails.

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
THUMBNAIL_SIDE = 480
THUMBNAIL_QUALITY = 70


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
    photo = read_photo(file, MAX_SIDE)
    if photo is None:
        return None
    exif = photo.getexif()  # date and place of the photo
    content = to_jpeg(photo, quality=QUALITY, exif=exif)
    return content if len(content) < file.size * MIN_GAIN else None


def make_thumbnail(file):
    """A small JPEG of the photo, or None if it cannot be read. `file` is not changed."""
    try:
        photo = read_photo(file, THUMBNAIL_SIDE)
    except UnidentifiedImageError:
        return None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        logger.warning("Thumbnail not made", exc_info=True)
        return None
    return photo and to_jpeg(photo, quality=THUMBNAIL_QUALITY)


def read_photo(file, side):
    """The photo upright, `side` pixels at most, or None: too large, or animated."""
    file.seek(0)
    with Image.open(file, formats=FORMATS) as image:
        # a JPEG is reduced while it is read, without its full size in memory
        image.draft("RGB", (side, side))
        if image.width * image.height > MAX_PIXELS:
            logger.warning("Photo too large to be reduced: %sx%s", *image.size)
            return None
        if image.format in ("PNG", "WEBP") and getattr(image, "n_frames", 1) > 1:
            return None
        # a phone saves the photo lying down, with the direction to display it
        photo = ImageOps.exif_transpose(image)
    photo.thumbnail((side, side), Image.Resampling.LANCZOS)
    return photo


def to_jpeg(photo, **options):
    if photo.has_transparency_data:
        photo = photo.convert("RGBA")
        page = Image.new("RGBA", photo.size, "white")
        photo = Image.alpha_composite(page, photo)
    output = BytesIO()
    photo.convert("RGB").save(output, "JPEG", optimize=True, **options)
    return output.getvalue()
