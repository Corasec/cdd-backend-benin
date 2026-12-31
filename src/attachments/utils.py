import posixpath
import uuid
from urllib.parse import unquote, urlsplit

PROOF_OF_WORK_DIRECTORY = "proof_of_work/"

OPTIONAL_FILES = {
    "télécharger la liste des membres du cda si existant",
    "liste de présence jour 3",
    # the app 1.0.0 can hide it: it uses the wrong numbers of this task as positions
    "fiche d'évaluation",
    "photo des résultats pour le groupe des minorités ethniques",
}


PHOTOS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def get_proof_of_work_key(url):
    """Return the storage key of a proof of work from its saved url, or None."""
    path = unquote(urlsplit(url).path)
    _, separator, name = path.partition(PROOF_OF_WORK_DIRECTORY)
    name = name.rstrip("/")
    if not separator or not name or ".." in name.split("/"):
        return None
    return PROOF_OF_WORK_DIRECTORY + name


def is_photo(url):
    """Whether the browsers can show the file as an image."""
    return posixpath.splitext(urlsplit(str(url or "")).path)[1].lower() in PHOTOS


def is_optional(name):
    """Whether an agent may complete a task without this file.

    The process does not say it: every file is required, except the ones asked with a
    condition ("Si...") and these ones.
    """
    name = " ".join(str(name or "").replace("’", "'").casefold().split())
    return name.startswith("si ") or name in OPTIONAL_FILES


def get_available_key(storage, file_name):
    """Return a storage key for `file_name` that does not overwrite an existing file."""
    key = PROOF_OF_WORK_DIRECTORY + file_name
    if storage.exists(key):
        root, extension = posixpath.splitext(file_name)
        key = f"{PROOF_OF_WORK_DIRECTORY}{root}-{uuid.uuid4().hex}{extension}"
    return key
