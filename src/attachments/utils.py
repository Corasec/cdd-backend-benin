import posixpath
import uuid
from urllib.parse import unquote, urlsplit

PROOF_OF_WORK_DIRECTORY = "proof_of_work/"


def get_proof_of_work_key(url):
    """Return the storage key of a proof of work from its saved url, or None."""
    path = unquote(urlsplit(url).path)
    _, separator, name = path.partition(PROOF_OF_WORK_DIRECTORY)
    name = name.rstrip("/")
    if not separator or not name or ".." in name.split("/"):
        return None
    return PROOF_OF_WORK_DIRECTORY + name


def get_available_key(storage, file_name):
    """Return a storage key for `file_name` that does not overwrite an existing file."""
    key = PROOF_OF_WORK_DIRECTORY + file_name
    if storage.exists(key):
        root, extension = posixpath.splitext(file_name)
        key = f"{PROOF_OF_WORK_DIRECTORY}{root}-{uuid.uuid4().hex}{extension}"
    return key
